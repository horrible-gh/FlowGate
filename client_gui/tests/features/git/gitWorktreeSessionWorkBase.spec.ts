import { afterEach, describe, expect, it } from 'vitest'
import type { FlowWorkBase, ProjectGitStatus } from '@/features/project'
import type { GitSource } from '@/features/git'
import { gitStatus } from '@testkit/seed/features/git/gitSourceFake'
import { flowWorkBase } from '@testkit/seed/features/git/worktreeData'
import {
  argsOf,
  countOf,
  disposeSessions,
  openFlow,
  P,
  setupSession,
  type Session,
} from '@testkit/seed/features/git/worktreeSessionFixture'
import { deferred } from '@testkit/time/deferred'
import { settle } from '@testkit/time/settle'

// The Flow work base is read by the session alone: when it is read and when not, and what the value shows.
// Flow A works on `feature/v0.2.0`; the project base is `main`, so the two stay apart by name.
const FLOW_A = { groupId: 'p.m.0001', name: 'A' }

// Flow A answers `feature/v0.2.0`; any other Flow answers `main`.
const answerOf = (groupId: string): FlowWorkBase => {
  if (groupId === FLOW_A.groupId) return flowWorkBase(FLOW_A.groupId, { workBaseRef: 'feature/v0.2.0', effectiveWorkBaseRef: 'feature/v0.2.0' })
  return flowWorkBase(groupId, { workBaseRef: 'main', effectiveWorkBaseRef: 'main' })
}

function setup(init: { gitStatus?: ProjectGitStatus | null; gitExtra?: Partial<GitSource> } = {}) {
  return setupSession({
    gitStatus: init.gitStatus === undefined ? gitStatus({ baseBranch: 'main' }) : init.gitStatus,
    gitExtra: init.gitExtra,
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

describe('gitWorktreeSession — Flow work base reads', () => {
  it('the gate opening reads it once: the effective work base, apart from the project base', async () => {
    const t = setup()
    expect(shown(t)).toEqual({ value: null, load: 'idle' })
    await open(t)
    expect(reads(t)).toEqual([FLOW_A.groupId])
    expect(shown(t)).toEqual({ value: 'feature/v0.2.0', load: 'ready' })
    expect(t.session.projectGit.value?.baseBranch).toBe('main')
  })

  it('nothing is read before git/status confirms Git on, with Git off or without an active Flow', async () => {
    const answer = deferred<ProjectGitStatus | null>()
    const t = setup()
    t.fake.once('loadStatus', () => answer.promise)
    await open(t)
    expect(t.session.gateOpen.value).toBe(false)
    expect(reads(t)).toEqual([])
    expect(shown(t)).toEqual({ value: null, load: 'idle' })
    answer.resolve(gitStatus({ baseBranch: 'main' }))
    await settle()
    expect(reads(t)).toEqual([FLOW_A.groupId])

    const off = setup({ gitStatus: gitStatus({ enabled: false, baseBranch: 'main' }) })
    await open(off)
    const noFlow = setup()
    await open(noFlow, null)
    for (const s of [off, noFlow]) {
      expect(reads(s)).toEqual([])
      expect(shown(s)).toEqual({ value: null, load: 'idle' })
    }
  })

  it('while the read runs the value is empty and loading; a legacy null shows the server fallback', async () => {
    const t = setup()
    const answer = holdNext(t)
    await open(t)
    expect(shown(t)).toEqual({ value: null, load: 'loading' })
    answer.resolve(flowWorkBase(FLOW_A.groupId, { workBaseRef: null, effectiveWorkBaseRef: 'main' }))
    await settle()
    expect(shown(t)).toEqual({ value: 'main', load: 'ready' })
  })

  it('no effective value at all is an empty value, never a synthesized main or project base', async () => {
    const t = setup()
    replyOnce(t, flowWorkBase(FLOW_A.groupId, { workBaseRef: null, effectiveWorkBaseRef: null }))
    await open(t)
    expect(shown(t)).toEqual({ value: null, load: 'ready' })
    replyOnce(t, flowWorkBase(FLOW_A.groupId, { effectiveWorkBaseRef: '  ' }))
    await t.session.refreshWorkBase()
    expect(shown(t)).toEqual({ value: null, load: 'ready' })
  })

  it('status and merge re-reads, a git status refresh, render-time reads and pane changes send no work-base read', async () => {
    const t = setup()
    await open(t)
    const e1 = countOf(t.wt, 'loadStatus')
    t.session.refresh()
    await settle()
    await t.git.refresh()
    await settle()
    t.session.toggleApply()
    t.session.toggleInfo('status')
    t.session.toggleInfo('diff')
    await settle()
    for (let i = 0; i < 3; i += 1) void t.session.state.workBase
    expect(countOf(t.wt, 'loadStatus')).toBeGreaterThan(e1)
    expect(reads(t)).toEqual([FLOW_A.groupId])
    expect(shown(t)).toEqual({ value: 'feature/v0.2.0', load: 'ready' })
  })

  it('refreshWorkBase reads again, empties the value until the answer and shares a running read', async () => {
    const t = setup()
    await open(t)
    const answer = holdNext(t)
    const first = t.session.refreshWorkBase()
    const second = t.session.refreshWorkBase()
    expect(second).toBe(first)
    expect(reads(t)).toEqual([FLOW_A.groupId, FLOW_A.groupId])
    expect(shown(t)).toEqual({ value: null, load: 'loading' })
    answer.resolve(answerOf(FLOW_A.groupId))
    await first
    expect(shown(t)).toEqual({ value: 'feature/v0.2.0', load: 'ready' })
    // Done: the next refresh is a new read.
    await t.session.refreshWorkBase()
    expect(reads(t)).toEqual([FLOW_A.groupId, FLOW_A.groupId, FLOW_A.groupId])
  })

  it('the first gate read and a refresh in the same context share one read', async () => {
    const t = setup()
    const answer = holdNext(t)
    await open(t)
    void t.session.refreshWorkBase()
    void t.session.refreshWorkBase()
    expect(reads(t)).toEqual([FLOW_A.groupId])
    answer.resolve(answerOf(FLOW_A.groupId))
    await settle()
    expect(shown(t)).toEqual({ value: 'feature/v0.2.0', load: 'ready' })
  })

  it('reads nothing while the gate is closed', async () => {
    const t = setup()
    await open(t, null)
    await t.session.refreshWorkBase()
    expect(reads(t)).toEqual([])
    expect(shown(t)).toEqual({ value: null, load: 'idle' })
  })
})

function replyOnce(t: T, value: FlowWorkBase): void {
  t.wt.once('loadWorkBase', async () => value)
}
