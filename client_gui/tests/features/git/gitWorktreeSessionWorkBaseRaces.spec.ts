import { afterEach, describe, expect, it } from 'vitest'
import type { FlowWorkBase } from '@/features/project'
import type { GitSource } from '@/features/git'
import { gitError, gitNetworkError, gitStatus } from '@testkit/seed/features/git/gitSourceFake'
import { flowWorkBase } from '@testkit/seed/features/git/worktreeData'
import {
  argsOf,
  countOf,
  disposeSessions,
  failOnce,
  openFlow,
  P,
  replyOnce,
  setupSession,
  type Session,
} from '@testkit/seed/features/git/worktreeSessionFixture'
import { deferred } from '@testkit/time/deferred'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

// The Flow work base when Flows and projects switch while a read is still out: a late answer of an older context
// applies nowhere, and switches within one turn read only the last context.
const FLOW_A = { groupId: 'p.m.0001', name: 'A' }
const G2 = 'p.m.0002'
const FLOW_B = { groupId: G2, name: 'B' }
const P2 = 'p2'
const G3 = 'p2.m.0001'

// Flow A answers `feature/v0.2.0`, Flow B `main`, the Flow of project p2 `release/p2`.
const answerOf = (groupId: string): FlowWorkBase => {
  if (groupId === FLOW_A.groupId) return flowWorkBase(FLOW_A.groupId, { workBaseRef: 'feature/v0.2.0', effectiveWorkBaseRef: 'feature/v0.2.0' })
  if (groupId === G2) return flowWorkBase(G2, { workBaseRef: 'main', effectiveWorkBaseRef: 'main' })
  return flowWorkBase(groupId, { projectId: P2, workBaseRef: 'release/p2', effectiveWorkBaseRef: 'release/p2' })
}

function setup(gitExtra: Partial<GitSource> = {}) {
  return setupSession({
    gitStatus: gitStatus({ baseBranch: 'main' }),
    gitExtra,
    wtExtra: { loadWorkBase: async (groupId: string) => answerOf(groupId) },
  })
}

type T = ReturnType<typeof setup>

const reads = (t: T) => argsOf(t.wt, 'loadWorkBase').map((args) => args[0])
const shown = (t: T) => ({ value: t.session.state.workBase, load: t.session.state.workBaseLoad })

const open = (t: Session, flow: { groupId: string; name: string } | null = FLOW_A, projectId: string = P) => openFlow(t, flow, projectId)

// The next work-base read waits for the test.
function holdNext(t: T) {
  const answer = deferred<FlowWorkBase>()
  t.wt.once('loadWorkBase', () => answer.promise)
  return answer
}

afterEach(() => {
  disposeSessions()
})

describe('gitWorktreeSession — Flow work base races', () => {
  it('a slow A answer after B was chosen applies nowhere', async () => {
    const t = setup()
    const slowA = holdNext(t)
    await open(t, FLOW_A)
    await open(t, FLOW_B)
    expect(reads(t)).toEqual([FLOW_A.groupId, G2])
    expect(shown(t)).toEqual({ value: 'main', load: 'ready' })
    slowA.resolve(answerOf(FLOW_A.groupId))
    await settle()
    expect(shown(t)).toEqual({ value: 'main', load: 'ready' })
  })

  it('a slow A failure after B was chosen changes neither the value nor the load state', async () => {
    const t = setup()
    const slowA = holdNext(t)
    await open(t, FLOW_A)
    const slowB = holdNext(t)
    await open(t, FLOW_B)
    slowA.reject(gitError(404, 'not_found'))
    await settle()
    expect(shown(t)).toEqual({ value: null, load: 'loading' })
    slowB.resolve(answerOf(G2))
    await settle()
    expect(shown(t)).toEqual({ value: 'main', load: 'ready' })
  })

  it('A to B to A: the first A read is neither shared nor applied', async () => {
    const t = setup()
    const firstA = holdNext(t)
    await open(t, FLOW_A)
    const b = holdNext(t)
    await open(t, FLOW_B)
    const secondA = holdNext(t)
    await open(t, FLOW_A)
    void t.session.refreshWorkBase()
    expect(reads(t)).toEqual([FLOW_A.groupId, G2, FLOW_A.groupId])
    firstA.resolve(flowWorkBase(FLOW_A.groupId, { effectiveWorkBaseRef: 'stale-a' }))
    b.resolve(answerOf(G2))
    await settle()
    expect(shown(t)).toEqual({ value: null, load: 'loading' })
    secondA.resolve(answerOf(FLOW_A.groupId))
    await settle()
    expect(shown(t)).toEqual({ value: 'feature/v0.2.0', load: 'ready' })
  })

  it('a project switch empties the value before the new answer; the old project answer is ignored', async () => {
    const t = setup()
    await open(t, FLOW_A)
    const oldRead = holdNext(t)
    void t.session.refreshWorkBase()
    const p2 = holdNext(t)
    await open(t, { groupId: G3, name: 'P2 flow' }, P2)
    expect(reads(t)).toEqual([FLOW_A.groupId, FLOW_A.groupId, G3])
    expect(shown(t)).toEqual({ value: null, load: 'loading' })
    oldRead.resolve(answerOf(FLOW_A.groupId))
    await settle()
    expect(shown(t)).toEqual({ value: null, load: 'loading' })
    p2.resolve(answerOf(G3))
    await settle()
    expect(shown(t)).toEqual({ value: 'release/p2', load: 'ready' })
  })

  it('removing the Flow empties the value and drops the running read; no read while there is none', async () => {
    const t = setup()
    await open(t)
    const running = holdNext(t)
    void t.session.refreshWorkBase()
    await open(t, null)
    expect(shown(t)).toEqual({ value: null, load: 'idle' })
    running.resolve(answerOf(FLOW_A.groupId))
    await settle()
    expect(shown(t)).toEqual({ value: null, load: 'idle' })
    expect(reads(t)).toEqual([FLOW_A.groupId, FLOW_A.groupId])
    // Choosing it again is a new read.
    await open(t, FLOW_A)
    expect(reads(t)).toEqual([FLOW_A.groupId, FLOW_A.groupId, FLOW_A.groupId])
    expect(shown(t)).toEqual({ value: 'feature/v0.2.0', load: 'ready' })
  })

  it('a closed gate empties the value and drops the running read; the reopened gate reads again', async () => {
    const t = setup()
    await open(t)
    const running = holdNext(t)
    void t.session.refreshWorkBase()
    failOnce(t.fake, 'loadStatus', gitError(500, 'git_error'))
    await t.git.refresh()
    await settle()
    expect(t.session.gateOpen.value).toBe(false)
    expect(shown(t)).toEqual({ value: null, load: 'idle' })
    running.resolve(answerOf(FLOW_A.groupId))
    await settle()
    expect(shown(t)).toEqual({ value: null, load: 'idle' })
    await t.git.refresh()
    await settle()
    expect(t.session.gateOpen.value).toBe(true)
    expect(reads(t)).toEqual([FLOW_A.groupId, FLOW_A.groupId, FLOW_A.groupId])
    expect(shown(t)).toEqual({ value: 'feature/v0.2.0', load: 'ready' })
  })

  it('dispose empties the value and the running answer applies nowhere', async () => {
    const t = setup()
    await open(t)
    const running = holdNext(t)
    void t.session.refreshWorkBase()
    t.session.dispose()
    expect(shown(t)).toEqual({ value: null, load: 'idle' })
    running.resolve(answerOf(FLOW_A.groupId))
    await settle()
    expect(shown(t)).toEqual({ value: null, load: 'idle' })
    await t.session.refreshWorkBase()
    expect(reads(t)).toEqual([FLOW_A.groupId, FLOW_A.groupId])
  })
})

// The context changes several times with no tick in between: the batched context watcher runs once and sees only the
// last context, and the work base must not follow an earlier one.
describe('gitWorktreeSession — Flow work base, switches within one turn', () => {
  it('A to B to A and a refresh in one turn: the first A read is neither shared nor applied', async () => {
    const t = setup()
    const firstA = holdNext(t)
    await open(t, FLOW_A)
    const running = t.session.refreshWorkBase()
    const secondA = holdNext(t)
    t.git.setContext(P, FLOW_B)
    t.git.setContext(P, FLOW_A)
    expect(shown(t)).toEqual({ value: null, load: 'idle' })
    const again = t.session.refreshWorkBase()
    expect(again).not.toBe(running)
    expect(reads(t)).toEqual([FLOW_A.groupId, FLOW_A.groupId])
    expect(shown(t)).toEqual({ value: null, load: 'loading' })
    firstA.resolve(flowWorkBase(FLOW_A.groupId, { effectiveWorkBaseRef: 'stale-a' }))
    await settle()
    // No B read, no second gate read for A.
    expect(reads(t)).toEqual([FLOW_A.groupId, FLOW_A.groupId])
    expect(shown(t)).toEqual({ value: null, load: 'loading' })
    secondA.resolve(answerOf(FLOW_A.groupId))
    await again
    expect(shown(t)).toEqual({ value: 'feature/v0.2.0', load: 'ready' })
  })

  it('A to B to A in one turn without a refresh: the gate reads the last A once; the old answer applies nowhere', async () => {
    const t = setup()
    const firstA = holdNext(t)
    await open(t, FLOW_A)
    const secondA = holdNext(t)
    t.git.setContext(P, FLOW_B)
    t.git.setContext(P, FLOW_A)
    firstA.resolve(flowWorkBase(FLOW_A.groupId, { effectiveWorkBaseRef: 'stale-a' }))
    await settle()
    expect(reads(t)).toEqual([FLOW_A.groupId, FLOW_A.groupId])
    expect(shown(t)).toEqual({ value: null, load: 'loading' })
    secondA.resolve(answerOf(FLOW_A.groupId))
    await settle()
    expect(shown(t)).toEqual({ value: 'feature/v0.2.0', load: 'ready' })
  })

  it('a refresh right after A to B (before any tick) reads B once: one read, shared and applied', async () => {
    const t = setup()
    await open(t, FLOW_A)
    expect(shown(t)).toEqual({ value: 'feature/v0.2.0', load: 'ready' })
    const b = holdNext(t)
    t.git.setContext(P, FLOW_B)
    expect(shown(t)).toEqual({ value: null, load: 'idle' })
    const first = t.session.refreshWorkBase()
    const second = t.session.refreshWorkBase()
    expect(second).toBe(first)
    expect(reads(t)).toEqual([FLOW_A.groupId, G2])
    await settle()
    expect(reads(t)).toEqual([FLOW_A.groupId, G2])
    expect(shown(t)).toEqual({ value: null, load: 'loading' })
    b.resolve(answerOf(G2))
    await settle()
    expect(reads(t)).toEqual([FLOW_A.groupId, G2])
    expect(shown(t)).toEqual({ value: 'main', load: 'ready' })
    // The batched context watcher still read the status for B once the turn ended.
    expect(argsOf(t.wt, 'loadStatus').at(-1)?.[0]).toBe(G2)
  })

  it('a slow A answer after A to B and a refresh in the same turn applies nowhere', async () => {
    const t = setup()
    const slowA = holdNext(t)
    await open(t, FLOW_A)
    const b = holdNext(t)
    t.git.setContext(P, FLOW_B)
    void t.session.refreshWorkBase()
    slowA.resolve(answerOf(FLOW_A.groupId))
    await settle()
    expect(shown(t)).toEqual({ value: null, load: 'loading' })
    b.resolve(answerOf(G2))
    await settle()
    expect(reads(t)).toEqual([FLOW_A.groupId, G2])
    expect(shown(t)).toEqual({ value: 'main', load: 'ready' })
  })

  it('removing the Flow empties the value at once, before any tick, and reads nothing', async () => {
    const t = setup()
    await open(t, FLOW_A)
    const running = holdNext(t)
    void t.session.refreshWorkBase()
    t.git.setContext(P, null)
    expect(t.session.gateOpen.value).toBe(false)
    expect(shown(t)).toEqual({ value: null, load: 'idle' })
    await t.session.refreshWorkBase()
    running.resolve(answerOf(FLOW_A.groupId))
    await settle()
    expect(reads(t)).toEqual([FLOW_A.groupId, FLOW_A.groupId])
    expect(shown(t)).toEqual({ value: null, load: 'idle' })
  })

  it('switches within one turn keep the confirm ticket and the status and merge reads of the last context', async () => {
    const t = setup()
    await open(t, FLOW_A)
    const held = t.session.ticket()
    expect(held).not.toBeNull()
    t.git.setContext(P, FLOW_B)
    expect(t.session.isCurrent(held!)).toBe(false)
    void t.session.refreshWorkBase()
    await settle()
    expect(t.session.isCurrent(held!)).toBe(false)
    expect(t.session.ticket()?.groupId).toBe(G2)
    expect(argsOf(t.wt, 'loadStatus').at(-1)?.[0]).toBe(G2)
    expect(argsOf(t.wt, 'loadManualMerge').at(-1)?.[0]).toBe(G2)
    expect(reads(t)).toEqual([FLOW_A.groupId, G2])
  })
})

describe('gitWorktreeSession — Flow work base answers', () => {
  it.each([
    ['another project', flowWorkBase(FLOW_A.groupId, { projectId: 'other', effectiveWorkBaseRef: 'feature/x' })],
    ['another Flow', flowWorkBase(G2, { effectiveWorkBaseRef: 'feature/x' })],
    ['a malformed ref', flowWorkBase(FLOW_A.groupId, { effectiveWorkBaseRef: 7 as unknown as string })],
    ['no answer', null as unknown as FlowWorkBase],
  ])('%s is refused: no value, a failed read', async (_name, answer) => {
    const t = setup()
    await open(t)
    replyOnce(t.wt, 'loadWorkBase', answer)
    await t.session.refreshWorkBase()
    expect(shown(t)).toEqual({ value: null, load: 'error' })
  })

  it.each([
    ['403', () => gitError(403, 'forbidden')],
    ['404', () => gitError(404, 'not_found')],
    ['network', () => gitNetworkError()],
  ])('a %s failure empties the value, not the last one nor the project base, and is not retried', async (_name, error) => {
    const clock = fakeClock()
    const t = setup()
    await open(t)
    expect(shown(t)).toEqual({ value: 'feature/v0.2.0', load: 'ready' })
    failOnce(t.wt, 'loadWorkBase', error())
    await t.session.refreshWorkBase()
    expect(shown(t)).toEqual({ value: null, load: 'error' })
    expect(t.session.projectGit.value?.baseBranch).toBe('main')
    // A failed display read decides nothing about worktree writes.
    expect(t.session.state.forbidden).toBe(false)
    await settle()
    await clock.advance(20)
    expect(reads(t)).toEqual([FLOW_A.groupId, FLOW_A.groupId])
  })

  it('a Git-off answer decides nothing about the gate or the project Git state', async () => {
    const t = setup()
    replyOnce(t.wt, 'loadWorkBase', flowWorkBase(FLOW_A.groupId, { gitEnabled: false, effectiveWorkBaseRef: null }))
    await open(t)
    expect(t.session.gateOpen.value).toBe(true)
    expect(t.git.state.status?.enabled).toBe(true)
    expect(shown(t)).toEqual({ value: null, load: 'ready' })
  })

  it('a re-read leaves the status order, the merge target and an open confirm ticket as they are', async () => {
    const t = setup()
    await open(t)
    const held = t.session.ticket()
    expect(held).not.toBeNull()
    const snapshot = () => ({
      status: countOf(t.wt, 'loadStatus'),
      merge: countOf(t.wt, 'loadManualMerge'),
      results: countOf(t.wt, 'loadMergeResults'),
      mergeTarget: t.session.state.mergeTarget,
      mergeSeq: t.session.state.mergeSeq,
      worktreeToken: t.session.state.status?.worktreeToken,
    })
    const before = snapshot()
    await t.session.refreshWorkBase()
    failOnce(t.wt, 'loadWorkBase', gitError(404, 'not_found'))
    await t.session.refreshWorkBase()
    await settle()
    expect(t.session.isCurrent(held!)).toBe(true)
    expect(snapshot()).toEqual(before)
  })
})
